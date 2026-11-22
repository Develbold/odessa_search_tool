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
- Two record kinds share this sidecar (no new file format): adjudication
  verdicts (``verdict`` in ALLOWED_VERDICTS, keyed by an export fact_id)
  and recall reports (``verdict == "missing"``, written only by
  ``record_recall_person`` / ``record_recall_fact`` with a
  ``missing/<12 hex>`` id digest that excludes the comment, so re-filing
  the same gap with a new comment lands on the same id and
  last-line-wins makes the newest filing the live one).
- ``unsure`` (M066, D204) is a live adjudication record that carries no
  polarity: the reviewer has seen the fact and cannot decide it from the
  document in front of them.  ``record()`` accepts it and ``load()``
  keeps last-line-wins across all four values, but ``resolved()`` -- the
  judged set every existing correct/incorrect count is built from --
  returns only ``JUDGED_VERDICTS`` (correct, incorrect), so adding
  ``unsure`` never moves a judged count.  A ``cleared`` tombstone after
  an ``unsure`` still retracts it and returns the fact to open.
- Reading side: ``resolved()`` returns live (non-cleared) judged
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
- Re-anchoring migration (M066/S03): ``migrate_verdicts`` is the one
  idempotent re-anchor pass behind the four offline scripts and the export
  pipeline.  It never rewrites or deletes a line; it only appends a record
  under a resolved current fact id when the stored id no longer names the
  fact -- and only when the target does not already hold a live record at
  least as new.  The resolver is injected (the store never learns how to
  parse an index), a dry run reports the same counts without writing, and
  the report carries numbers only (INV-05).
- Shared identity resolution and append rule (M066/S03/T02):
  ``fact_identity_index`` builds the two cross-crawl maps from one export,
  ``resolve_identity_target`` is the ONE tiered order behind the explorer's
  read path, the export hook and the offline scripts (``stable_fact_id`` ->
  drift-safe ``fact_id`` -> unique legacy ``stable_key``), and
  ``append_verdict_records`` is the ONE append-and-fsync batch every writer
  uses.  A tier that names more than one fact is never used (INV-02).
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

VERDICT_SCHEMA_VERSION = 2

#: Every value ``record()`` accepts.  ``cleared`` is the undo tombstone;
#: ``unsure`` is a live record that is deliberately not a polarity (see
#: :data:`JUDGED_VERDICTS`).
ALLOWED_VERDICTS: frozenset[str] = frozenset(
    {"correct", "incorrect", "unsure", "cleared"}
)

#: The verdicts that judge a fact.  ``resolved()`` answers exactly this
#: set, so every existing judged count (explorer summary, harness) is
#: unchanged by the arrival of ``unsure``; an unsure record lives in
#: ``load()`` and is bucketed separately (M066/S01, D204).
JUDGED_VERDICTS: frozenset[str] = frozenset({"correct", "incorrect"})

#: The verdicts the re-anchor migration carries to a new fact id.  It is
#: the judged set plus ``unsure``: an unsure record is live reviewer work
#: (M066, D204) and would otherwise be stranded by an id shift, but it
#: still carries no polarity, so re-anchoring it never moves a judged
#: count.  ``cleared`` is excluded -- it is a tombstone whose whole job is
#: to retract, so re-anchoring it would clear a different fact -- and
#: ``missing`` recall reports are keyed by a content digest, not by a fact
#: id, so they are never re-anchored.
MIGRATABLE_VERDICTS: frozenset[str] = JUDGED_VERDICTS | {"unsure"}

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


def _fact_display_name(info, owner) -> str:
    """The reviewer-facing name for one verdict-able fact.

    A ``FactEntry`` carries the person under ``owner`` (the same shape the
    explorer's ``_index_fact_map`` used to lack); an explorer map entry
    carries the already-rendered ``person_name`` flat on the entry.  Both
    shapes read through this one helper so the write path (cycle 1) and
    the read path (cycle 2) compute the identical stable key (R082).
    """
    if owner:
        return person_display_name(owner)
    name = _attr_or_key(info, "person_name")
    return str(name) if name else ""


def _fact_pair_label(info, owner) -> str:
    """The canonical two-person label for a relationship/marriage fact.

    ``FactEntry``'s owner names both endpoints; an explorer map entry
    keeps the pair flat (``person_name`` / ``person_b_name``).  Both are
    reduced by the one :func:`pair_display_name` rule.
    """
    if owner:
        return pair_display_name(
            _attr_or_key(owner, "person_a_name"),
            _attr_or_key(owner, "person_b_name"),
        )
    return pair_display_name(
        _attr_or_key(info, "person_name"), _attr_or_key(info, "person_b_name")
    )


def stable_key_for_fact(info) -> str:
    """The cross-cycle stable key for one verdict-able fact.

    Duck-typed over a ``FactEntry`` (review_harness) or the equivalent
    ``_index_fact_map`` value (review_explorer): reads ``kind``, ``entry``
    and ``owner`` via :func:`_attr_or_key`, and falls back to the flat
    ``person_name``/``person_b_name`` names when the entry carries no
    ``owner`` (the explorer's map shape).  The write path (cycle 1) and
    the read path (cycle 2) therefore compute the identical key (R082):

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
            _fact_display_name(info, owner), entry.get("field"), entry.get("value")
        )
    if kind == "warning":
        return stable_fact_key(
            _fact_display_name(info, owner), "warning", entry.get("text")
        )
    if kind == "relationship":
        return stable_fact_key(
            _fact_pair_label(info, owner), entry.get("type"), ""
        )
    if kind == "marriage":
        return stable_fact_key(
            _fact_pair_label(info, owner), entry.get("field"), entry.get("value")
        )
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

    def iter_lines(self, prefix: str = "review_verdicts", *, warn: bool = True):
        """Yield ``(lineno, raw, record)`` for every physical sidecar line.

        The ONE raw read path (M066/S03/T02): ``load()``, the offline
        migration scripts and the in-place key back-fill all read through
        it, so a malformed line is skipped, counted and warned about in
        exactly one place.  ``record`` is ``None`` for a malformed or
        fact_id-less line and ``raw`` is that line's original text (no
        trailing newline), so a caller that rewrites the file can preserve
        it verbatim.  Empty lines are skipped silently; a missing file is
        an empty iterator.

        The warning names *prefix*, the line number and the store path --
        never the line's content (INV-05: comments may carry real family
        data).
        """
        if not self.path.exists():
            return
        with open(self.path, encoding="utf-8") as fh:
            for lineno, raw in enumerate(fh, start=1):
                raw = raw.rstrip("\n")
                if not raw.strip():
                    continue
                try:
                    obj = json.loads(raw)
                except json.JSONDecodeError:
                    if warn:
                        print(
                            f"{prefix}: skipping malformed line {lineno} in {self.path}",
                            file=sys.stderr,
                        )
                    yield lineno, raw, None
                    continue
                if (
                    not isinstance(obj, dict)
                    or not isinstance(obj.get("fact_id"), str)
                    or not obj["fact_id"]
                ):
                    if warn:
                        print(
                            f"{prefix}: skipping record without fact_id at line "
                            f"{lineno} in {self.path}",
                            file=sys.stderr,
                        )
                    yield lineno, raw, None
                    continue
                yield lineno, raw, obj

    def _iter_records(self, warn: bool):
        """Shared JSONL iterator. Yields one parsed dict per good line,
        ``None`` per malformed line.  When *warn* is True, malformed lines
        emit exactly one stderr line per bad record (the same messages
        ``load()`` historically used).  Missing file is an empty iterator.
        Empty lines are skipped silently."""
        if not warn:
            # Silent mode: parse without printing, sharing the same guards
            # (a non-object or fact_id-less line is skipped, not fatal).
            for _lineno, _raw, obj in self.iter_lines(warn=False):
                yield obj
            return
        for _lineno, _raw, obj in self.iter_lines():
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
        """Return only live judged verdicts (``JUDGED_VERDICTS``).

        ``cleared`` tombstones are dropped (the fact returns to open),
        ``unsure`` is dropped because it carries no polarity -- it must
        never move a judged count (M066, D204) -- and recall reports
        (``verdict == "missing"``) are excluded so the verdict consumers
        — the explorer's ``GET /api/verdicts`` and the harness verdict
        path — stay pure; live recalls come from ``recalls()``.
        ``load()`` still answers every record, unsure included.

        A verdict value outside the known vocabulary can only come from
        store drift (a hand-edited sidecar): it is dropped from the judged
        view but reported on stderr, so the drop is never silent — the
        same fail-loudly shape the consumers apply to drift they can see.
        The warning names the fact id and the path, never the comment
        (INV-05: comments may carry real family data).
        """
        records: dict[str, dict] = {}
        for fact_id, rec in self.load().items():
            verdict = rec.get("verdict")
            if verdict in JUDGED_VERDICTS:
                records[fact_id] = rec
            elif verdict in ALLOWED_VERDICTS or verdict == VERDICT_MISSING:
                # Known live state intentionally outside the judged view:
                # unsure, a cleared tombstone, or a recall report.
                continue
            else:
                print(
                    f"review_verdicts: skipping record with unsupported verdict "
                    f"value {verdict!r} for fact {fact_id} in {self.path}",
                    file=sys.stderr,
                )
        return records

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
        that id, which ``recalls()`` then drops.  Clearing an ``unsure``
        record works the same way: the tombstone drops it from every live
        view and the fact returns to open.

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
        append_verdict_records(self, [entry])


# ----------------------------------------------------------------------
# Shared identity resolution + append rule (M066/S03/T02)
# ----------------------------------------------------------------------

#: The tiered resolution order the review explorer, the export hook and the
#: three append-only scripts all consult, strongest identity first.  Each
#: tier is skipped when the record stores no value for it.
RESOLUTION_TIERS: tuple[str, ...] = ("stable_fact_id", "fact_id", "stable_key")


@dataclass(frozen=True)
class FactIdentityIndex:
    """One export's two cross-crawl identity maps (M048/S04, D151).

    ``stable_fact_id`` is the content identity the index exports beside
    every fact; ``stable_key`` is the legacy name+field+value fallback for
    records written before the field existed.  A fact whose entry carries
    no identity is omitted, so an empty identity can never match an empty
    stored field.  The values are lists because one identity may name more
    than one fact -- the callers refuse such an identity (INV-02).
    """

    stable_fact_id: dict[str, list[str]]
    stable_key: dict[str, list[str]]

    def ids_for(self, tier: str, value: str) -> list[str]:
        """The fact ids one stored identity names (empty when unknown)."""
        if not value:
            return []
        if tier == "stable_fact_id":
            return self.stable_fact_id.get(value, [])
        if tier == "stable_key":
            return self.stable_key.get(value, [])
        return []


def fact_identity_index(facts_by_id) -> FactIdentityIndex:
    """Build both identity maps over one export's ``fact_id -> fact`` map.

    *facts_by_id* values are duck-typed exactly like
    :func:`stable_fact_id_for_fact` / :func:`stable_key_for_fact`: a review
    ``FactEntry`` (the harness/scripts) or the explorer's
    ``_index_fact_map`` dict entry.  This is the one builder; the explorer's
    ``ReviewSession.fact_identity_index`` and the scripts' local map
    builders all delegate here so the write path, the read path and the
    offline migrations cannot drift (R082).
    """
    by_stable_fact_id: dict[str, list[str]] = {}
    by_stable_key: dict[str, list[str]] = {}
    for fact_id, fact in facts_by_id.items():
        stable_fact_id = stable_fact_id_for_fact(fact)
        if stable_fact_id:
            by_stable_fact_id.setdefault(stable_fact_id, []).append(fact_id)
        stable_key = stable_key_for_fact(fact)
        if stable_key:
            by_stable_key.setdefault(stable_key, []).append(fact_id)
    return FactIdentityIndex(
        stable_fact_id=by_stable_fact_id, stable_key=by_stable_key
    )


@dataclass(frozen=True)
class IdentityTarget:
    """The current fact one stored record resolves to.

    ``fact`` is the index entry that resolved it (a ``FactEntry`` or the
    explorer's dict entry), so a caller can stamp the TARGET's owner and
    identity on the appended record instead of inheriting the stale
    source's.  ``matched_by`` names the tier (the same vocabulary the
    scripts report to the operator).
    """

    fact_id: str
    matched_by: str
    fact: object


@dataclass(frozen=True)
class IdentityResolution:
    """One record's resolution outcome: a target, or why there is none.

    ``reason`` is ``"resolved"``, ``"unverifiable"`` (the record stores no
    identity for any consulted tier -- the migration refuses to back-fill
    one from a shifted index), ``"gone"`` (an identity was stored but names
    nothing now) or ``"ambiguous"`` (it names more than one fact -- never
    guessed, INV-02).
    """

    target: IdentityTarget | None
    reason: str

    @property
    def fact_id(self) -> str | None:
        return self.target.fact_id if self.target is not None else None


def _stored_identity(record: dict, field_name: str) -> str:
    """One stored identity field as a non-empty string, or ``""``.

    A hand-edited line can carry a non-string value (``null``, a number, an
    object); such a record degrades to "no identity" for that tier instead
    of raising -- the read path rejects the identity, never the fact or the
    person (INV-03).
    """
    value = record.get(field_name)
    return value if isinstance(value, str) and value else ""


def verdict_agrees_with_fact(record: dict, fact) -> bool:
    """Whether a record's ``fact_id`` still names the fact it denotes (M048).

    The tier-2 (``fact_id``) drift check, fail-closed only where there is
    evidence to compare: no stored ``stable_key`` (a legacy record) or an
    unknown kind whose key cannot be computed is not refused on a
    fabricated mismatch; otherwise the stored key must equal the key the
    current entry computes.  A mismatch means a later crawl reused the
    ``fact_id`` for different content, so the verdict is rejected -- never
    the fact or the person (INV-03 shape).
    """
    if fact is None:
        return False
    stored = record.get("stable_key") or ""
    if not stored:
        return True
    fact_key = stable_key_for_fact(fact)
    if not fact_key:
        return True
    return stored == fact_key


def resolve_identity_target(
    record: dict,
    *,
    facts_by_id,
    index: "FactIdentityIndex | None" = None,
    tiers: tuple[str, ...] = RESOLUTION_TIERS,
    stop_on_ambiguous: bool = False,
) -> IdentityResolution:
    """The current fact id one stored record names, or why it names none.

    *facts_by_id* is the current export's ``fact_id -> fact`` map and
    *index* its :class:`FactIdentityIndex` (built here when omitted).
    *tiers* selects which identities this caller trusts, in order: the
    explorer and the export hook consult all three, the carry-forward
    migration trusts the legacy key alone, and the re-anchor migration
    trusts whichever stored identity the record carries.

    A tier naming exactly one fact resolves; one naming more than one is
    never guessed (INV-02) -- it is ``ambiguous`` and, when
    *stop_on_ambiguous* is true, the walk stops there (the scripts report
    that classification), otherwise it falls through to the next
    independently checked identity (the explorer's read path).  A tier with
    no stored value is skipped, so ``unverifiable`` means the record carries
    no identity at all for the consulted tiers.
    """
    if index is None:
        index = fact_identity_index(facts_by_id)

    consulted = False
    ambiguous = False
    for tier in tiers:
        if tier == "fact_id":
            stored_id = _stored_identity(record, "fact_id")
            if not stored_id:
                continue
            consulted = True
            fact = facts_by_id.get(stored_id)
            if fact is not None and verdict_agrees_with_fact(record, fact):
                return IdentityResolution(
                    IdentityTarget(stored_id, "fact_id", fact), "resolved"
                )
            continue

        stored_value = _stored_identity(record, tier)
        if not stored_value:
            continue
        consulted = True
        ids = index.ids_for(tier, stored_value)
        if len(ids) == 1:
            fact_id = ids[0]
            return IdentityResolution(
                IdentityTarget(fact_id, tier, facts_by_id[fact_id]), "resolved"
            )
        if len(ids) > 1:
            ambiguous = True
            if stop_on_ambiguous:
                return IdentityResolution(None, "ambiguous")

    if not consulted:
        return IdentityResolution(None, "unverifiable")
    return IdentityResolution(None, "ambiguous" if ambiguous else "gone")


def append_verdict_records(store: "VerdictStore | Path | str", records) -> int:
    """Append *records* as JSONL lines in one batch; return the count.

    The ONE append path: ``VerdictStore.record``/``clear``/``record_recall_*``
    and every migration writer (the export hook and the three append-only
    scripts) go through it.  Append-only by construction -- the file is
    opened for append and each record is one physical line; nothing is ever
    rewritten, reordered or deleted.  One ``fsync`` covers the whole batch,
    so a many-record migration pays one flush instead of one per line.

    Raises the underlying ``OSError`` for a read-only dir or a full disk: a
    failed append must never be reported as a successful migration.
    """
    if not isinstance(store, VerdictStore):
        store = VerdictStore(Path(store))
    lines = []
    for record in records:
        line = json.dumps(record, ensure_ascii=False)
        assert "\n" not in line, "json.dumps produced an embedded newline"
        lines.append(line)
    if not lines:
        return 0
    with open(store.path, "a", encoding="utf-8") as fh:
        for line in lines:
            fh.write(line + "\n")
        fh.flush()
        os.fsync(fh.fileno())
    return len(lines)


# ----------------------------------------------------------------------
# Re-anchoring migration (M066/S03) -- one idempotent pass
# ----------------------------------------------------------------------


@dataclass(frozen=True)
class VerdictMigrationReport:
    """Numbers-only outcome of one :func:`migrate_verdicts` pass.

    ``checked`` is the number of latest-per-fact-id records read from the
    sidecar.  ``appended`` is the count of re-anchored lines this pass
    writes -- or, for a dry run, the count it *would* write (``dry_run``
    says which kind of run produced the report).  ``skipped`` counts the
    records deliberately left alone: a non-migratable verdict (cleared
    tombstone, recall report, unknown value), a record already under its
    resolved id, a target whose live record is at least as new, and a
    superseded duplicate.  ``unmatched`` counts records the injected
    resolver could not name (the fact is gone, or every identity it
    carries is ambiguous).

    ``summary_line`` renders numbers only: a record's stable key embeds
    the reviewer's name and its comment may carry real family data, so
    neither is ever echoed (INV-05).
    """

    checked: int = 0
    appended: int = 0
    skipped: int = 0
    unmatched: int = 0
    dry_run: bool = False

    def as_dict(self) -> dict:
        """The report as a plain dict (the pipeline logs it, tests assert it)."""
        return {
            "checked": self.checked,
            "appended": self.appended,
            "skipped": self.skipped,
            "unmatched": self.unmatched,
            "dry_run": self.dry_run,
        }

    def summary_line(self) -> str:
        return (
            f"review_verdicts: migration checked={self.checked} "
            f"appended={self.appended} skipped={self.skipped} "
            f"unmatched={self.unmatched} dry_run={str(self.dry_run).lower()}"
        )


def _reanchored_record(source: dict, target_fact_id: str) -> dict:
    """The JSON line appended for one re-anchored record.

    The record keeps the reviewer's content verbatim -- ``verdict``,
    ``comment`` and the ORIGINAL ``recorded_at`` (a fresh stamp would
    destroy provenance and reorder the sidecar's newest-wins view) -- and
    keeps the identity fields that resolved it: if ``stable_fact_id``
    named the target, the target's own id is that same value; if the
    legacy ``stable_key`` named it uniquely, the target's key is that same
    value.  So the appended record resolves to *itself* on the next pass,
    which is what makes the migration idempotent.

    ``person_id``/``fact_kind`` are inherited from the source: the
    resolver contract is id-only, so the store cannot re-derive the
    target's owner.  A missing ``recorded_at`` (a hand-edited line) is
    stamped with one now, so the appended record is the live one instead
    of being invisible to the newest-wins ordering.
    """
    record = {
        "schema_version": VERDICT_SCHEMA_VERSION,
        "fact_id": target_fact_id,
        "verdict": source["verdict"],
        "comment": source.get("comment", ""),
        "person_id": source.get("person_id", ""),
        "fact_kind": source.get("fact_kind", ""),
        "recorded_at": source.get("recorded_at")
        or datetime.now(timezone.utc).isoformat(),
    }
    if source.get("stable_key"):
        record["stable_key"] = source["stable_key"]
    if source.get("stable_fact_id"):
        record["stable_fact_id"] = source["stable_fact_id"]
    return record


def _target_already_live(live_record: dict | None, source: dict) -> bool:
    """Whether *live_record* makes appending *source*'s content pointless.

    Two independent guards, both needed for convergence:

    - identical content (verdict, comment, original ``recorded_at``): the
      target already carries exactly this judgment, so a second pass
      appends nothing;
    - a live record at least as new as the source: an operator's fresher
      manual re-review (or a previous pass's re-anchored line) wins, and
      an older stranded duplicate can never resurrect itself as the
      newest line.
    """
    if live_record is None:
        return False
    if (
        live_record.get("verdict") == source["verdict"]
        and live_record.get("comment", "") == source.get("comment", "")
        and live_record.get("recorded_at", "") == source.get("recorded_at", "")
    ):
        return True
    return (live_record.get("recorded_at") or "") >= (
        source.get("recorded_at") or ""
    )


def migrate_verdicts(
    store: "VerdictStore | Path | str",
    resolve: Callable[[dict], str | None],
    *,
    dry_run: bool = False,
) -> VerdictMigrationReport:
    """Re-anchor stranded sidecar records onto current fact ids; idempotent.

    *store* is a :class:`VerdictStore` (or its path).  *resolve* is the
    injected resolver: it receives one latest-per-fact-id record and
    answers the current export's fact id that record names, or ``None``
    when no identity it carries resolves unambiguously.  The intended
    implementation is the explorer's tiered order -- ``stable_fact_id``
    then a drift-safe ``fact_id`` then a unique legacy ``stable_key`` --
    which is exactly ``ReviewSession.resolve_fact_target``; tests inject
    a plain callable.  Keeping it injected is what lets the store stay
    stdlib-only and index-agnostic.

    Contract:

    - **Append-only.**  No existing line is rewritten, reordered or
      deleted; every write is one new JSONL line at the end
      (:meth:`VerdictStore._append`).  A returned report never claims a
      line that is not in the file.
    - **Only a changed binding is appended.**  ``resolve(rec) == rec
      ["fact_id"]`` (or ``None`` for an unresolvable record) appends
      nothing; only a record whose resolved target differs from its
      stored id is re-anchored.  ``cleared`` tombstones and ``missing``
      recall reports are never migrated (see
      :data:`MIGRATABLE_VERDICTS`).
    - **Idempotent.**  A second pass over the same sidecar appends zero
      lines: the re-anchored record now sits under the target id, and the
      target-already-live guard (identical content, or a live record at
      least as new) drops the still-present source record.  Two stranded
      sources that resolve to one target are deduplicated per target:
      the newest ``recorded_at`` wins, ties break by source ``fact_id``
      ascending (the explorer's ``_reviewed_by_key`` rule).
    - **Dry run.**  ``dry_run=True`` computes and returns exactly the
      counts an apply would report (``appended`` is the would-append
      count) and writes nothing at all.
    - **Name-free.**  The report carries counts only; the returned
      dataclass has no field for a comment, key or name (INV-05).

    A missing sidecar is an empty pass (``checked == 0``).  Malformed
    lines are skipped by ``load()`` with its line-number-only stderr
    warning, and this pass never rewrites them.
    """
    if not isinstance(store, VerdictStore):
        store = VerdictStore(Path(store))

    records = store.load()
    skipped = 0
    unmatched = 0
    candidates: list[dict] = []

    for stored_fact_id, record in records.items():
        verdict = record.get("verdict")
        if verdict not in MIGRATABLE_VERDICTS:
            # A cleared tombstone must not follow its fact (it would clear
            # the new binding), and a recall report is keyed by a content
            # digest no fact id can equal.
            skipped += 1
            continue
        target_fact_id = resolve(record)
        if not target_fact_id:
            unmatched += 1
            continue
        if target_fact_id == stored_fact_id:
            skipped += 1
            continue
        if _target_already_live(records.get(target_fact_id), record):
            skipped += 1
            continue
        candidates.append(
            {
                "source_fact_id": stored_fact_id,
                "target_fact_id": target_fact_id,
                "record": record,
            }
        )

    # Deduplicate per target: newest recorded_at wins, ties break by
    # source fact_id ascending.  Losers are counted skipped -- they were
    # checked, resolved, and deliberately not appended.
    by_target: dict[str, dict] = {}
    for candidate in candidates:
        target = candidate["target_fact_id"]
        current = by_target.get(target)
        if current is None:
            by_target[target] = candidate
        elif _candidate_is_newer(candidate, current):
            by_target[target] = candidate
            skipped += 1
        else:
            skipped += 1

    appended = 0
    if not dry_run:
        # One shared append batch (the same path every other migration
        # writer uses), one fsync for the whole pass.
        appended = append_verdict_records(
            store,
            [
                _reanchored_record(by_target[target]["record"], target)
                for target in sorted(by_target)
            ],
        )
    else:
        appended = len(by_target)

    return VerdictMigrationReport(
        checked=len(records),
        appended=appended,
        skipped=skipped,
        unmatched=unmatched,
        dry_run=dry_run,
    )


def _candidate_is_newer(candidate: dict, current: dict) -> bool:
    """The explorer's one ordering rule over two planned candidates:
    higher ``recorded_at`` wins; a tie breaks toward the smaller source
    ``fact_id`` (ascending)."""
    candidate_date = candidate["record"].get("recorded_at") or ""
    current_date = current["record"].get("recorded_at") or ""
    if candidate_date != current_date:
        return candidate_date > current_date
    return candidate["source_fact_id"] < current["source_fact_id"]
