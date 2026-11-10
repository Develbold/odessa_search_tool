"""Verdict store for the review workbench (S03; recall reports S04).

Contract:
- Append-only: records are never overwritten or deleted from disk; a
  ``"cleared"`` tombstone is the only way to retract a verdict or a
  recall report, and the raw line stays in the file as history.
- One JSON line per record, and exactly one physical line per write call
  even when the comment contains newline characters; malformed lines are
  skipped with a stderr warning that names the line number and the store
  path but never echoes the line's content (INV-05: comments may carry
  real family data).
- Two record kinds share this sidecar (no new file format): polarity
  verdicts (``verdict`` in ALLOWED_VERDICTS, keyed by an export fact_id)
  and recall reports (``verdict == "missing"``, written only by
  ``record_recall_person`` / ``record_recall_fact`` with a
  ``missing/<12 hex>`` id digest that excludes the comment, so re-filing
  the same gap with a new comment lands on the same id and
  last-line-wins makes the newest filing the live one).
- Reading side: ``resolved()`` returns live (non-cleared) polarity
  verdicts only, ``recalls()`` returns live recall records only, and
  ``load()`` returns every record keyed by fact_id (last line wins).
- Stable fact identity (M048/S04): ``stable_fact_id_for_fact`` reads the
  cross-crawl ``stable_fact_id`` the review index now exports beside each
  fact (D151).  ``record`` and ``record_recall_fact`` persist it
  additively when the caller supplies one (the explorer does, from the
  index entry); a record that carries none keeps the on-disk shape of a
  pre-change record and the legacy ``stable_key`` remains the fallback.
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

import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

VERDICT_SCHEMA_VERSION = 2

ALLOWED_VERDICTS: frozenset[str] = frozenset({"correct", "incorrect", "cleared"})

# Recall reports carry verdict "missing" but it is deliberately NOT in
# ALLOWED_VERDICTS: the generic record() path — and therefore the
# explorer's POST /api/verdicts route, which passes the body's verdict
# straight through — can never fabricate a recall record.  Only the
# record_recall_* methods below write it.
VERDICT_MISSING = "missing"

# Relationship vocabulary for a missing-person recall: the relation of
# the missing person to the anchor person.  Given together with the
# anchor or not at all (both-or-neither).
RECALL_RELATIONS: frozenset[str] = frozenset(
    {"parent", "child", "sibling", "spouse"}
)

# Vital fields a missing-fact recall may name.  Restated from
# review_export._VITAL_FIELDS: this module is stdlib-only and imports no
# odessa_tool module, so tests/test_review_verdicts.py pins the two lists
# against each other instead (the same mirror-pin pattern as the harness
# role buckets).
RECALL_FACT_FIELDS: tuple[str, ...] = (
    "birth_year",
    "birth_place",
    "death_year",
    "death_place",
    "sex",
)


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


def _recall_digest_id(payload: str) -> str:
    """Content-digest recall id: ``missing/`` + first 12 hex of sha1."""
    digest = hashlib.sha1(payload.encode("utf-8")).hexdigest()
    return f"missing/{digest[:12]}"


def _normalize_key_part(text) -> str:
    """Casefold and collapse internal whitespace for one stable-key part.

    ``"  Wilhelm \t GRUNEBERG "`` → ``"wilhelm gruneberg"`` so a re-run's
    shifted person/fact ids still resolve to the same key even when the
    name's case or spacing drifted between cycles.
    """
    return " ".join(str(text).split()).casefold()


def stable_fact_key(name, field, value) -> str:
    """Cross-cycle fact identity: ``"<name>|<field>|<value>"``, each part
    normalized via :func:`_normalize_key_part`.

    The reviewer's name + field + value is the identity that survives a
    re-run's shifted person/fact ids; a future cycle cannot reconstruct
    the old cycle's name/field/value from the new index, so callers
    persist this key on the sidecar at write time.
    """
    return "|".join(
        (_normalize_key_part(name), _normalize_key_part(field), _normalize_key_part(value))
    )


def _attr_or_key(obj, key, default=None):
    """Duck-typed field read: dict key first, then attribute.

    ``stable_key_for_fact`` must read a ``FactEntry`` (review_harness, an
    attribute-holding dataclass) and the equivalent ``_index_fact_map``
    value (review_explorer, a dict) with the same code path, so a
    fact_id-shifted cycle computes the identical key from either shape.
    """
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def person_display_name(person) -> str:
    """The reviewer-facing display name for one person entry.

    ``"<primary_given> <primary_surname>"`` with surrounding whitespace
    stripped -- the same rule the explorer's ``_person_name`` uses, so a
    person fact and a warning on the same person share one name part
    (R082: the write path and read path agree).
    """
    return (
        f"{person.get('primary_given') or ''} {person.get('primary_surname') or ''}"
    ).strip()


def pair_display_name(a_name, b_name) -> str:
    """The canonical two-person label: the two names casefolded and
    alphabetized, joined by ``" / "``.

    Mirrors the explorer's ``_pair_name`` grouping rule.  A missing name
    contributes nothing, so an unnamed endpoint sorts on its partner
    alone; direction is preserved by the caller, never by this key.
    """
    parts = sorted(part.casefold() for part in (a_name or "", b_name or "") if part)
    return " / ".join(parts)


def stable_key_for_fact(info) -> str:
    """The cross-cycle stable key for one verdict-able fact.

    Duck-typed over a ``FactEntry`` (review_harness) or the equivalent
    ``_index_fact_map`` value (review_explorer): reads ``kind``, ``entry``
    and ``owner`` via :func:`_attr_or_key`, so the write path (cycle 1)
    and the read path (cycle 2) compute the identical key (R082):

    - person:       name = the person's display name, field/value = the
      person fact;
    - warning:      name = display name, field ``"warning"``, value = the
      warning text;
    - relationship: name = the sorted pair, field = the edge type,
      value = "";
    - marriage:     name = the sorted pair, field/value = the marriage
      fact.

    Unknown kinds answer ``""`` -- a key that never matches a stored
    record -- so an unexpected kind degrades to "not reviewed" instead
    of fabricating a match (INV-03 shape).
    """
    kind = _attr_or_key(info, "kind")
    entry = _attr_or_key(info, "entry") or {}
    owner = _attr_or_key(info, "owner") or {}
    if kind == "person":
        return stable_fact_key(
            person_display_name(owner), entry.get("field"), entry.get("value")
        )
    if kind == "warning":
        return stable_fact_key(
            person_display_name(owner), "warning", entry.get("text")
        )
    if kind == "relationship":
        pair = pair_display_name(
            _attr_or_key(owner, "person_a_name"), _attr_or_key(owner, "person_b_name")
        )
        return stable_fact_key(pair, entry.get("type"), "")
    if kind == "marriage":
        pair = pair_display_name(
            _attr_or_key(owner, "person_a_name"), _attr_or_key(owner, "person_b_name")
        )
        return stable_fact_key(pair, entry.get("field"), entry.get("value"))
    return ""


def stable_fact_id_for_fact(info) -> str:
    """The cross-crawl fact identity for one verdict-able fact (M048/S04,
    D151).

    Duck-typed exactly like :func:`stable_key_for_fact`, over a
    ``FactEntry`` (review_harness) or the equivalent
    ``_index_fact_map`` value (review_explorer).  A current index exports
    an explicit ``stable_fact_id`` beside every fact, so it is returned
    verbatim; the person/warning entries also carry a ``stable_id`` on
    their owner (or entry), so the id can be re-derived when only that
    field is present.

    A kind/entry that carries neither field answers ``""`` -- a value
    that never matches a stored record -- so an old index, an unknown
    kind, or a malformed entry degrades to "unresolvable" instead of
    fabricating a binding (the same fail-closed shape as
    :func:`stable_key_for_fact`).  Relationship and marriage entries
    need two endpoint stable ids that this duck-typed shape does not
    carry; they must supply their exported ``stable_fact_id``.
    """
    kind = _attr_or_key(info, "kind")
    entry = _attr_or_key(info, "entry") or {}
    owner = _attr_or_key(info, "owner") or {}
    stored = (
        _attr_or_key(entry, "stable_fact_id")
        or _attr_or_key(info, "stable_fact_id")
        or ""
    )
    if isinstance(stored, str) and stored:
        return stored

    stable_id = (
        _attr_or_key(owner, "stable_id")
        or _attr_or_key(entry, "stable_id")
        or _attr_or_key(info, "stable_id")
        or ""
    )
    if not isinstance(stable_id, str) or not stable_id:
        return ""
    if kind == "person":
        field = entry.get("field")
        return f"{stable_id}/{field}" if field else ""
    if kind == "warning":
        text = entry.get("text")
        if text is None:
            return ""
        digest = hashlib.sha1(
            f"{stable_id}\x00{text}".encode("utf-8")
        ).hexdigest()[:12]
        return f"warn/{stable_id}/{digest}"
    return ""


def _recall_person_id(
    given: str, surname: str, relation: str | None, anchor_person_id: str | None
) -> str:
    """Deterministic id for a missing-person recall report.

    sha1 over the kind-tagged NUL-joined payload (the literal string
    "person", then given, surname, relation and anchor_person_id, each
    pair separated by a NUL byte), first 12 hex chars; absent parts
    digest as the empty string.  The comment is deliberately excluded so
    re-filing the same gap with a new comment lands on the same id
    (last-line-wins) and identical filings are idempotent.
    """
    return _recall_digest_id(
        "\x00".join(
            ("person", given or "", surname or "", relation or "", anchor_person_id or "")
        )
    )


def _recall_fact_id(person_id: str, field: str, value: str) -> str:
    """Deterministic id for a missing-fact recall report.

    sha1 over the kind-tagged NUL-joined payload (the literal string
    "fact", then person_id, field and value, each pair separated by a
    NUL byte), first 12 hex chars; the comment is deliberately excluded
    (see ``_recall_person_id``).
    """
    return _recall_digest_id("\x00".join(("fact", person_id or "", field, str(value))))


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

    def _iter_records(self, warn: bool):
        """Shared JSONL iterator. Yields one parsed dict per good line,
        ``None`` per malformed line.  When *warn* is True, malformed lines
        emit exactly one stderr line per bad record (the same messages
        ``load()`` historically used).  Missing file is an empty iterator.
        Empty lines are skipped silently."""
        if not self.path.exists():
            return
        with open(self.path, encoding="utf-8") as fh:
            for lineno, raw in enumerate(fh, start=1):
                raw = raw.rstrip("\n")
                if not raw:
                    continue
                try:
                    obj = json.loads(raw)
                except json.JSONDecodeError:
                    if warn:
                        print(
                            f"review_verdicts: skipping malformed line {lineno} in {self.path}",
                            file=sys.stderr,
                        )
                    yield None
                    continue
                fact_id = obj.get("fact_id")
                if not fact_id:
                    if warn:
                        print(
                            f"review_verdicts: skipping record without fact_id at line {lineno} in {self.path}",
                            file=sys.stderr,
                        )
                    yield None
                    continue
                yield obj

    def load(self) -> dict[str, dict]:
        """Read all records from the JSONL file, last-line-wins per fact_id.

        A missing file is treated as an empty store (not an error).
        Malformed lines are skipped with a stderr warning that names the
        line number and the store path but never echoes the line's content
        (INV-05: comments may carry real family data).
        """
        records: dict[str, dict] = {}
        for obj in self._iter_records(warn=True):
            if obj is not None:
                records[obj["fact_id"]] = obj
        return records

    def malformed_lines(self) -> int:
        """Count unparsable sidecar lines silently (no stderr output).

        A missing file is a fresh export and returns 0.  Empty lines are
        not counted.  This shares the same parse loop as ``load()`` so the
        count and the live store view stay consistent.
        """
        return sum(1 for obj in self._iter_records(warn=False) if obj is None)

    def resolved(self) -> dict[str, dict]:
        """Return only live (non-cleared) polarity verdicts.

        Recall reports (``verdict == "missing"``) are excluded so the
        verdict consumers — the explorer's ``GET /api/verdicts`` and the
        harness verdict path — stay pure; live recalls come from
        ``recalls()``.  ``load()`` still answers every record.
        """
        return {
            fid: rec
            for fid, rec in self.load().items()
            if rec.get("verdict") not in (VERDICT_MISSING, "cleared")
        }

    def recalls(self) -> dict[str, dict]:
        """Return live (non-cleared) recall reports keyed by fact_id.

        A recall tombstoned via ``clear()`` drops out here (its last
        line carries ``verdict == "cleared"``); the raw lines stay in
        the file, as for any record (append-only).
        """
        return {
            fid: rec
            for fid, rec in self.load().items()
            if rec.get("verdict") == VERDICT_MISSING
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
        stable_key: str = "",
        stable_fact_id: str = "",
    ) -> dict:
        """Validate and append a verdict record; return the persisted dict.

        Raises ValueError for an invalid verdict or an empty fact_id.
        Guarantees exactly one physical line per call even when *comment*
        contains newline characters.

        *stable_key*, when non-empty, is stored as ``"stable_key"`` on the
        record so a later cycle can match the fact back to a prior verdict;
        when empty the field is omitted entirely so a pre-change record
        "carries no key" (additive field only).

        *stable_fact_id* (M048/S04, D151), when non-empty, is stored as
        ``"stable_fact_id"`` -- the cross-crawl content identity the index
        exports beside the fact, which names it unambiguously where the
        legacy ``stable_key`` cannot.  Omitted when empty, exactly like
        ``stable_key``, so a legacy record stays byte-identical.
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
        if stable_key:
            entry["stable_key"] = stable_key
        if stable_fact_id:
            entry["stable_fact_id"] = stable_fact_id
        self._append(entry)
        return entry

    def clear(self, *, fact_id: str, person_id: str, fact_kind: str) -> dict:
        """Append a ``"cleared"`` tombstone for *fact_id*; return the record.

        Also the tombstone path for recall reports: passing a recall's
        fact_id/person_id/fact_kind appends ``verdict == "cleared"`` on
        that id, which ``recalls()`` then drops.

        Inherits the latest record's ``stable_key`` and ``stable_fact_id``
        (default "") so a cleared tombstone keeps the fact "reviewed"
        across cycles under either identity.
        """
        prior = self.load().get(fact_id, {})
        return self.record(
            fact_id=fact_id,
            verdict="cleared",
            comment="",
            person_id=person_id,
            fact_kind=fact_kind,
            stable_key=prior.get("stable_key", ""),
            stable_fact_id=prior.get("stable_fact_id", ""),
        )

    # ------------------------------------------------------------------
    # Recall reports (S04) — the only writers of verdict "missing"
    # ------------------------------------------------------------------

    def record_recall_person(
        self,
        *,
        given: str,
        surname: str,
        relation: str | None = None,
        anchor_person_id: str | None = None,
        comment: str = "",
    ) -> dict:
        """Validate and append a missing-person recall; return the record.

        Reports a person the review knows is missing from the export: at
        least one name part is required, and ``relation`` (the missing
        person's relationship to the anchor) and ``anchor_person_id`` (a
        person the export does have) are both-or-neither.  The id is a
        content digest that excludes the comment, so re-filing the same
        gap with a new comment updates the same id (last-line-wins).
        Validation happens before any append: a rejected report leaves
        the file untouched.

        Raises ValueError for empty name parts, a relation/anchor
        mismatch, or a relation outside RECALL_RELATIONS.
        """
        if not given and not surname:
            raise ValueError(
                "a missing-person recall needs at least one non-empty name part"
            )
        if bool(relation) != bool(anchor_person_id):
            raise ValueError(
                "relation and anchor_person_id are both-or-neither: got "
                f"relation={relation!r}, anchor_person_id={anchor_person_id!r}"
            )
        if relation is not None and relation not in RECALL_RELATIONS:
            raise ValueError(
                f"Invalid relation {relation!r}; allowed: {sorted(RECALL_RELATIONS)}"
            )

        entry = {
            "schema_version": VERDICT_SCHEMA_VERSION,
            "fact_id": _recall_person_id(given, surname, relation, anchor_person_id),
            "verdict": VERDICT_MISSING,
            "recall_kind": "person",
            "given": given,
            "surname": surname,
            "relation": relation,
            "anchor_person_id": anchor_person_id,
            "comment": comment,
            "person_id": anchor_person_id or "",
            "fact_kind": "recall_person",
            "recorded_at": datetime.now(timezone.utc).isoformat(),
        }
        self._append(entry)
        return entry

    def record_recall_fact(
        self,
        *,
        person_id: str,
        field: str,
        value: str,
        comment: str = "",
        stable_key: str = "",
        stable_fact_id: str = "",
    ) -> dict:
        """Validate and append a missing-fact recall; return the record.

        Reports a vital fact the review knows is missing for a person
        the export does have: *field* must be one of RECALL_FACT_FIELDS
        and *value* is the claimed value the export should carry.  The
        id is a content digest that excludes the comment; validation
        happens before any append.

        *stable_key* and *stable_fact_id* are stored the same way as
        :meth:`record` (omitted when empty) so a recall_fact folded row can
        carry the cross-cycle "reviewed" marker under either identity.

        Raises ValueError for an empty person_id, a field outside the
        vital vocabulary, or an empty value.
        """
        if not person_id:
            raise ValueError("person_id must be a non-empty string")
        if field not in RECALL_FACT_FIELDS:
            raise ValueError(
                f"Invalid recall field {field!r}; allowed: {list(RECALL_FACT_FIELDS)}"
            )
        if not value:
            raise ValueError("value must be a non-empty string")

        entry = {
            "schema_version": VERDICT_SCHEMA_VERSION,
            "fact_id": _recall_fact_id(person_id, field, value),
            "verdict": VERDICT_MISSING,
            "recall_kind": "fact",
            "person_id": person_id,
            "field": field,
            "value": value,
            "comment": comment,
            "fact_kind": "recall_fact",
            "recorded_at": datetime.now(timezone.utc).isoformat(),
        }
        if stable_key:
            entry["stable_key"] = stable_key
        if stable_fact_id:
            entry["stable_fact_id"] = stable_fact_id
        self._append(entry)
        return entry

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
