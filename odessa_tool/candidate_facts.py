"""Relationship candidates awaiting human review (M055).

This module is the durable sidecar behind the M055 review gate: the parsers
for the non-Bessarabian relationship formats (``SPOUSE``, ``Sterbhagen``,
``OTHERH``) emit a :class:`CandidateFact` for every relationship the source
text states, and a human later accepts or rejects it in the review explorer.
Nothing here is applied to the graph -- the module is annotation-only and
never mutates a ``PersonGraph`` or any other artefact.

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

The append-only JSONL store that persists candidates and their
accept/reject status lives here too (T02/T03); when it lands, its read-only
``projection()`` is the API contract the review explorer serializes.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from enum import Enum
from typing import Any

__all__ = [
    "CANDIDATE_KINDS",
    "CANDIDATE_STATUSES",
    "CandidateFact",
    "CandidateKind",
    "CandidateStatus",
    "candidate_stable_id",
    "candidate_to_dict",
]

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


def candidate_to_dict(candidate: CandidateFact) -> dict[str, Any]:
    """Serialize a candidate to the review projection shape.

    Every field of :class:`CandidateFact` is present exactly once, in the
    documented order, with ``None`` for an unread value -- a stable shape
    is what the review explorer serializes.  ``status`` is deliberately
    absent: status belongs to the store (a candidate is pending until a
    reviewer decides), so the projection adds it per stored candidate.
    """
    return {
        "format": candidate.format,
        "kind": candidate.kind,
        "role": candidate.role,
        "subject_name": candidate.subject_name,
        "relative_name": candidate.relative_name,
        "document_url": candidate.document_url,
        "row_index": candidate.row_index,
        "evidence_snippet": candidate.evidence_snippet,
        "subject_birth_year": candidate.subject_birth_year,
        "subject_birth_place": candidate.subject_birth_place,
        "relative_birth_year": candidate.relative_birth_year,
        "relative_birth_place": candidate.relative_birth_place,
        "marriage_year": candidate.marriage_year,
        "marriage_place": candidate.marriage_place,
    }
