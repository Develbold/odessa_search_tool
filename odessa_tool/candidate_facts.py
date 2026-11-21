"""Relationship candidates awaiting human review (M055).

This module is the durable sidecar behind the M055 review gate: the parsers
for the non-Bessarabian relationship formats (``SPOUSE``, ``Sterbhagen``,
``OTHERH``) emit a :class:`CandidateFact` for every relationship the source
text states, and a human later accepts or rejects it in the review explorer.
Nothing here is applied to the graph -- the module is annotation-only and
never mutates a ``PersonGraph`` or any other artefact.  Application is a
separate, gate-reusing pass over an accepted decision:
``crawl.apply_accepted_candidates`` (M055/S05/T02).

Stdlib-only by design (D200): this module imports no ``odessa_tool`` module,
so the S02-S04 parsers can ``from .candidate_facts import CandidateFact``
inside ``non_bessarabian.py`` without a circular import.  The candidate's
``format`` is therefore a plain string carrying the ``DocumentFormat`` value
(e.g. ``"SPOUSE"``) rather than an import of the enum.

Stable identity (D201)
----------------------
Every candidate carries a content-derived id, :func:`candidate_stable_id`:
the full 40-hex sha1 of the candidate's identity-relevant fields, NUL-joined.
A re-crawl renumbers ``P<n>`` person handles and may rediscover a document in
a different order, so nothing positional may enter the digest.  The identity
is exactly:

``format | kind | role | subject_name | relative_name | subject_birth_year |
subject_birth_place | relative_birth_year | relative_birth_place |
document_url``

Endpoint *names* and birth *places* are normalized by casefold plus internal
whitespace collapse -- never by edit distance or phonetic key, so two
spellings of one name stay two identities (INV-02).  For
``kind == "marriage"`` the two endpoints (name + birth data) are sorted
before hashing, so one couple yields one id regardless of which spouse the
parser saw first.

``row_index`` and ``evidence_snippet`` are provenance, not identity: they
locate the claim in a document for the reviewer, and they stay out of the
digest.  ``document_url`` *is* identity, because a candidate is a specific
evidence claim ("this document says A is B's spouse"), not a name-only
relationship.

The store (T02)
---------------
:class:`CandidateStore` persists candidates and their review status in an
append-only JSONL file at a caller-supplied, gitignored path (INV-05: the
file carries real family data, so it must never live in version control):

- one JSON object per physical line, written with
  ``json.dumps(..., ensure_ascii=False)`` + newline + flush + fsync, so a
  crash cannot leave a half-written record behind a reported success;
- one line per write, never an in-place edit.  A reviewer's accept/reject
  is a *new* line, so the earlier status stays on disk as history and
  ``load()`` resolves the newest line per ``candidate_id``
  (last-line-wins);
- a missing file is an empty store, and a malformed line is skipped with a
  stderr warning that names the line number and the store path but never
  the line content (INV-05: a snippet may carry real family data);
- the file is a pure annotation sidecar: this module never mutates a
  ``PersonGraph``, an export, or any other artefact.

A record is the candidate's :func:`candidate_to_dict` projection plus
``schema_version``, ``candidate_id``, ``status`` and ``recorded_at``, so
re-reading the store yields the complete candidate without consulting the
source document again.

Read-only API projection (the explorer contract)
-----------------------------------------------
:meth:`CandidateStore.projection` is what the review explorer's HTTP layer
serializes (S05).  It returns a ``list[dict]`` -- JSON-serializable as-is --
with exactly one entry per stored candidate, **sorted by ``candidate_id``**,
so two projections of one store produce byte-identical JSON.  A missing
store file projects as ``[]`` (never an error).

Each entry carries ``candidate_id`` (``str``, the 40-hex
:func:`candidate_stable_id`) together with every
:func:`candidate_to_dict` field, unchanged: ``format`` (``str``, the
``DocumentFormat`` value), ``kind`` (``str``, one of
:data:`CANDIDATE_KINDS`), ``role`` (``str``), ``subject_name`` (``str``),
``relative_name`` (``str``), ``document_url`` (``str``), ``row_index``
(``int``), ``evidence_snippet`` (``str``), ``subject_birth_year``
(``int | None``), ``subject_birth_place`` (``str | None``),
``relative_birth_year`` (``int | None``), ``relative_birth_place``
(``str | None``), ``marriage_year`` (``int | None``) and ``marriage_place``
(``str | None``).  A ``None`` means "the parser did not read it" for the
last seven; ``marriage_*`` is meaningful only for ``kind == "marriage"``.
The store then adds ``status`` (``str``, one of :data:`CANDIDATE_STATUSES`:
``"pending"``, ``"accepted"``, ``"rejected"``) and ``recorded_at``
(``str``, the ISO-8601 UTC timestamp of the newest line for that id).

The projection never fabricates a value and never invents a status: every
field comes verbatim from the newest stored record.  It opens no outbound
connection and **writes nothing** -- projecting is a pure read of the JSONL
file, so loading a review page can never mutate the store, the graph, or
any other artefact (this module stays annotation-only).
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any

__all__ = [
    "CANDIDATE_KINDS",
    "CANDIDATE_STATUSES",
    "CANDIDATE_STORE_SCHEMA_VERSION",
    "CandidateFact",
    "CandidateKind",
    "CandidateStatus",
    "CandidateStore",
    "candidate_stable_id",
    "candidate_store_path_for_index",
    "candidate_to_dict",
]

#: Version of the on-disk record shape; bumped when a field changes meaning.
CANDIDATE_STORE_SCHEMA_VERSION = 1

#: NUL is the field separator inside the stable-id payload.  It cannot occur
#: in the normalized text fields (whitespace collapse removes control
#: whitespace but NUL is not whitespace, so a stray NUL in a name is the one
#: theoretical collision surface -- and a name field carrying a NUL is
#: already corrupt input, not a candidate).
_FIELD_SEP = "\x00"


class CandidateKind(str, Enum):
    """The relationship a candidate asserts."""

    SPOUSE = "spouse"
    PARENT_CHILD = "parent-child"
    MARRIAGE = "marriage"


class CandidateStatus(str, Enum):
    """A candidate's review state; ``pending`` until a reviewer decides."""

    PENDING = "pending"
    ACCEPTED = "accepted"
    REJECTED = "rejected"


CANDIDATE_KINDS: frozenset[str] = frozenset(kind.value for kind in CandidateKind)
CANDIDATE_STATUSES: frozenset[str] = frozenset(
    status.value for status in CandidateStatus
)


def _plain_text(value: Any) -> str:
    """A vocabulary value as a plain string, tolerating a ``str`` enum.

    ``DocumentFormat.SPOUSE`` and a relative :class:`CandidateKind` member
    are both ``str`` subclasses, but ``str(member)`` is ``"Class.MEMBER"``
    on Python 3.11+, which would corrupt the digest.  Reading ``.value``
    keeps the identity a function of the vocabulary value alone.
    """
    if isinstance(value, Enum):
        value = value.value
    if value is None:
        return ""
    return str(value)


def _normalize(text: Any) -> str:
    """Casefold and collapse internal whitespace for one identity part.

    ``"  Wilhelm \\t GRUNEBERG "`` -> ``"wilhelm gruneberg"``.  No edit
    distance, no phonetic key, no transliteration: INV-02 says a near-miss
    spelling is a different person, so it is a different identity.
    """
    if text is None:
        return ""
    return " ".join(str(text).split()).casefold()


def _birth_text(value: Any) -> str:
    """A birth year as identity text; ``None`` digests as the empty string."""
    return "" if value is None else str(value)


@dataclass(frozen=True)
class CandidateFact:
    """One relationship-bearing non-Bessarabian document row, pre-review.

    ``kind`` and ``role`` are strings (the vocabulary values above and the
    subject's explicit role label from the source table).  ``subject_name``
    is the person the crawl was reading the document for; ``relative_name``
    is the other endpoint.  Birth data is optional because a row often
    states none -- ``None`` means "the parser did not read it", never "the
    source was blank".  ``marriage_year``/``marriage_place`` are meaningful
    only for ``kind == "marriage"``.

    ``row_index`` and ``evidence_snippet`` are provenance for the reviewer
    (which row, verbatim line) and are deliberately excluded from
    :func:`candidate_stable_id`.
    """

    #: The DocumentFormat value, e.g. ``"SPOUSE"`` (a plain string, D200).
    format: str
    #: One of :data:`CANDIDATE_KINDS`.
    kind: str
    #: The subject's explicit role label in the source table, e.g. "husband".
    #: For ``kind == "marriage"`` it must be direction-free ("spouse"):
    #: endpoint order is canonicalized in the stable id, so a groom/bride
    #: label that follows the subject would defeat that canonicalization.
    role: str
    subject_name: str
    relative_name: str
    #: The document the row was read from (identity, not provenance).
    document_url: str
    #: Zero-based row index inside the document (provenance only).
    row_index: int
    #: The verbatim raw line, for the reviewer (provenance only, INV-05).
    evidence_snippet: str
    subject_birth_year: int | None = None
    subject_birth_place: str | None = None
    relative_birth_year: int | None = None
    relative_birth_place: str | None = None
    marriage_year: int | None = None
    marriage_place: str | None = None

    def __post_init__(self) -> None:
        """Canonicalize the vocabulary fields and reject an unknown kind.

        ``format`` and ``kind`` are stored as plain strings even when a
        caller passes the matching ``str`` enum member.  An unknown
        ``kind`` raises before any candidate exists -- a candidate the
        store cannot classify is a parser bug, and hashing it would mint
        an identity no reviewer vocabulary covers.
        """
        kind_value = _plain_text(self.kind)
        if kind_value not in CANDIDATE_KINDS:
            raise ValueError(
                f"Invalid candidate kind {self.kind!r}; allowed: {sorted(CANDIDATE_KINDS)}"
            )
        object.__setattr__(self, "format", _plain_text(self.format))
        object.__setattr__(self, "kind", kind_value)


def candidate_stable_id(candidate: CandidateFact) -> str:
    """The cross-crawl, content-derived identity of one candidate (D201).

    A full 40-hex sha1 over the NUL-joined identity fields.  Nothing about
    the crawl's run order enters: a re-crawl that renumbers ``P<n>``
    handles reconstructs the identical candidate content and therefore the
    identical id, which is what lets a prior accept/reject decision
    reattach.

    For ``kind == "marriage"`` the two endpoints are sorted (name, birth
    year, birth place) before hashing, so the two orderings of one couple
    produce one id.  That canonicalization holds only while ``role`` is
    direction-free (see :attr:`CandidateFact.role`); a parser that labels
    the endpoint "groom" or "bride" by subject position would hash a
    different role for each ordering.  For every other kind the subject and
    relative are distinct roles and are *not* sortable -- swapping them
    names a different claim.
    """
    parts: list[str] = [
        _plain_text(candidate.format),
        _plain_text(candidate.kind),
        _plain_text(candidate.role),
    ]

    if candidate.kind == CandidateKind.MARRIAGE.value:
        endpoints = sorted(
            (
                (
                    _normalize(candidate.subject_name),
                    _birth_text(candidate.subject_birth_year),
                    _normalize(candidate.subject_birth_place),
                ),
                (
                    _normalize(candidate.relative_name),
                    _birth_text(candidate.relative_birth_year),
                    _normalize(candidate.relative_birth_place),
                ),
            )
        )
        for endpoint in endpoints:
            parts.extend(endpoint)
    else:
        parts.extend(
            (
                _normalize(candidate.subject_name),
                _normalize(candidate.relative_name),
                _birth_text(candidate.subject_birth_year),
                _normalize(candidate.subject_birth_place),
                _birth_text(candidate.relative_birth_year),
                _normalize(candidate.relative_birth_place),
            )
        )

    parts.append(_plain_text(candidate.document_url).strip())

    payload = _FIELD_SEP.join(parts)
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()


#: The candidate fields in projection order.  :func:`candidate_to_dict`
#: and :meth:`CandidateStore.projection` both read this one tuple, so the
#: on-disk record and the API contract cannot drift apart.
_CANDIDATE_FIELD_NAMES: tuple[str, ...] = (
    "format",
    "kind",
    "role",
    "subject_name",
    "relative_name",
    "document_url",
    "row_index",
    "evidence_snippet",
    "subject_birth_year",
    "subject_birth_place",
    "relative_birth_year",
    "relative_birth_place",
    "marriage_year",
    "marriage_place",
)


def candidate_to_dict(candidate: CandidateFact) -> dict[str, Any]:
    """Serialize a candidate to the review projection shape.

    Every field of :class:`CandidateFact` is present exactly once, in the
    documented order, with ``None`` for an unread value -- a stable shape
    is what the review explorer serializes.  ``status`` is deliberately
    absent: status belongs to the store (a candidate is pending until a
    reviewer decides), so the projection adds it per stored candidate.
    """
    return {field: getattr(candidate, field) for field in _CANDIDATE_FIELD_NAMES}


def _utc_now() -> str:
    """The write timestamp, UTC and unambiguous, as ``VerdictStore`` does."""
    return datetime.now(timezone.utc).isoformat()


def candidate_store_path_for_index(index_path: Path) -> Path:
    """Derive the candidate JSONL sidecar path from a ``_review.json`` index.

    ``GruneWoltdamm_Wilhelm_review.json`` ->
    ``GruneWoltdamm_Wilhelm_review_candidates.jsonl``

    The same convention ``review_verdicts.store_path_for_index`` uses for the
    verdict sidecar: a sibling of the index, never escaping its parent
    directory, and a name an operator can guess from the export.  If the
    index name does not end in ``_review.json`` the fallback appends
    ``_candidates.jsonl`` to the stem.

    The store carries real family data, so the caller must keep it under a
    gitignored results directory (INV-05) -- like the verdict sidecar, it is
    named after a gitignored artifact, never a tracked one.
    """
    index_path = Path(index_path)
    name = index_path.name
    if name.endswith("_review.json"):
        stem = name[: -len("_review.json")]
        return index_path.parent / f"{stem}_review_candidates.jsonl"
    return index_path.parent / f"{index_path.stem}_candidates.jsonl"


class CandidateStore:
    """Append-only, durable candidate store backed by a JSONL file.

    Mirrors ``review_verdicts.VerdictStore``: one physical line per write,
    flush + fsync before returning, and last-line-wins on read.  The store
    is deliberately dumb about the crawl -- it never derives a candidate
    from document text, it only persists what a parser handed it, which is
    what lets a re-crawl re-record the same content and land on the same
    ``candidate_id`` with its prior status intact (D201).

    A missing file is an empty store, never an error: the first
    :meth:`record_candidate` creates it.

    Load profile: every read parses the whole file and every write consults
    it once to carry the current status forward, so a bulk record/review
    pass is quadratic in candidate count.  That is deliberate and bounded --
    the store's unit is one review export (hundreds of candidates, a few
    hundred KB): measured 500 candidates record in ~1.0 s and 500 review
    decisions in ~1.9 s, while each individual decision stays ~4 ms, which
    is what the reviewer feels.  Beyond that range (order 10^3-10^4
    candidates) a batch write or a stat-validated parse cache is the
    escalation, not a behaviour change here.
    """

    def __init__(self, path: Path) -> None:
        #: Caller-supplied path; expected to sit under a gitignored results
        #: directory (INV-05), never in the repository tree.
        self.path = Path(path)

    @classmethod
    def for_index(cls, index_path: Path) -> "CandidateStore":
        """The store annotating one review export (the sibling sidecar)."""
        return cls(candidate_store_path_for_index(index_path))

    # ------------------------------------------------------------------
    # Write side
    # ------------------------------------------------------------------

    def record_candidate(self, candidate: CandidateFact) -> dict[str, Any]:
        """Append *candidate* and return the persisted record.

        The record is written with ``status == "pending"`` unless the same
        ``candidate_id`` already has a status on disk, in which case the
        current status is carried forward: a re-crawl re-derives the same
        candidate content, and its earlier accept/reject decision must
        survive that re-record rather than silently resetting to pending.

        Re-recording is idempotent in *state* (the candidate's fields and
        status are unchanged) but, like every append-only store, it does
        write a line -- the file's history is never rewritten.

        Raises TypeError when handed something that is not a
        :class:`CandidateFact`; an unclassifiable object has no stable id
        and must not be minted into the store.
        """
        if not isinstance(candidate, CandidateFact):
            raise TypeError(
                "record_candidate expects a CandidateFact, got "
                f"{type(candidate).__name__}"
            )
        candidate_id = candidate_stable_id(candidate)
        entry: dict[str, Any] = {
            "schema_version": CANDIDATE_STORE_SCHEMA_VERSION,
            "candidate_id": candidate_id,
        }
        entry.update(candidate_to_dict(candidate))
        entry["status"] = self.status_of(candidate_id)
        entry["recorded_at"] = _utc_now()
        self._append(entry)
        return entry

    def set_status(
        self, candidate_id: str, status: str | CandidateStatus
    ) -> dict[str, Any]:
        """Append a review decision for *candidate_id*; return the record.

        *status* must be one of :data:`CANDIDATE_STATUSES`; an unknown
        value raises ``ValueError`` *before* any append, so a rejected
        decision leaves the file byte-identical.  The whole candidate
        record is rewritten with the new status (append-only: the previous
        line stays on disk), which keeps ``load()`` able to answer the
        candidate's fields from the newest line alone.

        An unknown ``candidate_id`` raises ``ValueError``: a status with
        no candidate behind it would be a review decision about nothing,
        and writing it would shadow a later, genuine record.
        """
        status_value = _plain_text(status)
        if status_value not in CANDIDATE_STATUSES:
            raise ValueError(
                f"Invalid candidate status {status_value!r}; "
                f"allowed: {sorted(CANDIDATE_STATUSES)}"
            )

        current = self.load().get(candidate_id)
        if current is None:
            raise ValueError(
                f"Unknown candidate_id {candidate_id!r}; "
                "record_candidate() must run first"
            )

        entry = dict(current)
        entry["schema_version"] = CANDIDATE_STORE_SCHEMA_VERSION
        entry["candidate_id"] = candidate_id
        entry["status"] = status_value
        entry["recorded_at"] = _utc_now()
        self._append(entry)
        return entry

    # ------------------------------------------------------------------
    # Read side
    # ------------------------------------------------------------------

    def _iter_records(self, warn: bool):
        """Yield one parsed record per good line, ``None`` per bad line.

        A missing file yields nothing (an empty store).  Blank lines are
        skipped silently -- they carry no record and no data.  When *warn*
        is true, one stderr line per bad record names its line number and
        the store path, never its content (INV-05).
        """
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
                        self._warn_skip("malformed line", lineno)
                    yield None
                    continue
                if not isinstance(obj, dict):
                    if warn:
                        self._warn_skip("non-object line", lineno)
                    yield None
                    continue
                candidate_id = obj.get("candidate_id")
                if not isinstance(candidate_id, str) or not candidate_id:
                    if warn:
                        self._warn_skip("record without candidate_id at", lineno)
                    yield None
                    continue
                record_status = obj.get("status")
                if record_status not in CANDIDATE_STATUSES:
                    # Fail closed: a status outside the vocabulary is not a
                    # decision anyone made, so the record is unreadable
                    # rather than silently treated as pending.
                    if warn:
                        self._warn_skip("record with an unknown status at", lineno)
                    yield None
                    continue
                yield obj

    def _warn_skip(self, problem: str, lineno: int) -> None:
        """Warn about one skipped line without echoing its content."""
        print(
            f"candidate_facts: skipping {problem} {lineno} in {self.path}",
            file=sys.stderr,
        )

    def load(self) -> dict[str, dict[str, Any]]:
        """All candidates keyed by ``candidate_id``, last line wins.

        Each value is the newest record for that id: the candidate's own
        fields plus ``status`` and ``recorded_at``.  A missing file is an
        empty store; malformed lines (unparsable JSON, no ``candidate_id``,
        a status outside the vocabulary) are skipped with a stderr warning
        that names only the line number and the store path (INV-05).
        """
        records: dict[str, dict[str, Any]] = {}
        for obj in self._iter_records(warn=True):
            if obj is not None:
                records[obj["candidate_id"]] = obj
        return records

    def projection(self) -> list[dict[str, Any]]:
        """The read-only API projection the review explorer serializes.

        One dict per stored candidate, sorted by ``candidate_id`` (so two
        projections of one store are byte-identical), each carrying the
        :func:`candidate_to_dict` fields plus ``candidate_id``, ``status``
        and ``recorded_at`` from the newest line.  The module docstring is
        the field-by-field contract; S05's HTTP layer must serialize this
        shape unchanged.

        Pure read: :meth:`load` opens the file ``"r"`` and this method
        writes nothing, creates nothing, and mutates no candidate state.
        A missing file projects as ``[]`` rather than raising, so a first
        run before any candidate was recorded still serves an empty page.

        Values are taken verbatim from the stored record -- never
        re-derived from a ``CandidateFact`` and never defaulted to anything
        but the documented ``None`` -- so a consumer can trust that what it
        sees is what a reviewer's decision was recorded against.  The one
        non-content field is ``recorded_at``, the wall clock of the newest
        write; it is per-store, not part of candidate identity.
        """
        rows: list[dict[str, Any]] = []
        for candidate_id, record in sorted(self.load().items()):
            row: dict[str, Any] = {"candidate_id": candidate_id}
            for field in _CANDIDATE_FIELD_NAMES:
                row[field] = record.get(field)
            row["status"] = record["status"]
            row["recorded_at"] = record.get("recorded_at")
            rows.append(row)
        return rows

    def status_of(self, candidate_id: str) -> str:
        """The current status for *candidate_id*; ``"pending"`` if absent.

        A candidate the store has never seen is pending by definition --
        the parser emitted it and no reviewer has decided yet.  This is the
        default that lets :meth:`record_candidate` write one record shape
        for both the first and every later crawl.
        """
        record = self.load().get(candidate_id)
        if record is None:
            return CandidateStatus.PENDING.value
        return str(record["status"])

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _append(self, entry: dict[str, Any]) -> None:
        """Write exactly one physical line and make it durable.

        ``json.dumps`` escapes an embedded newline in ``evidence_snippet``
        (or any other string field), so a multi-line source line still
        occupies one JSONL line; the assert pins that invariant instead of
        trusting it silently.
        """
        line = json.dumps(entry, ensure_ascii=False)
        assert "\n" not in line, "json.dumps produced an embedded newline"
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
            fh.flush()
            os.fsync(fh.fileno())
